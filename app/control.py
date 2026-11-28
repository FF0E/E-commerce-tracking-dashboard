"""The Control page: database checks for the live demonstration that no other screen shows.

Each check runs against the live database through the application's own MySQL account and returns the
database's own answer: the plan of an important query exactly as the application runs it, MySQL refusing
a direct table write by that account, and the workflow procedure refusing an action for a role that may
not take it. Every statement is fixed in this file; nothing the browser sends becomes SQL.
"""
from collections import namedtuple
from datetime import datetime, time as day_start, timedelta
import time

from flask import Blueprint, g, jsonify, render_template, session

from .api import AUDIT_RECORD_SQL, MONTHLY_SALES_SQL, PLACED_SQL, body, db, invalid, meta, ok, plain
from .auth import current_user, requires
from .db import DatabaseError
from .grids import GRIDS

bp = Blueprint('control', __name__)

# Grids build their SQL for a viewer; the plans use the staff view, or one customer's view for "My orders".
Viewer = namedtuple('Viewer', 'is_customer account_id')
STAFF = Viewer(False, None)


def _today():
    start = datetime.combine(db().query_one('SELECT UTC_DATE() AS d')['d'], day_start.min)
    return start, start + timedelta(days=1)


def _orders(args, viewer=STAFF):
    sql, params, _ = GRIDS['orders'].page_sql(viewer, args)
    return sql, params


def _customer_orders():
    customer = db().query_one("SELECT AccountID FROM UserAccount WHERE RoleCode='CUSTOMER' ORDER BY AccountID LIMIT 1")
    return _orders({}, Viewer(True, customer['AccountID']))


def _last_month():
    first = _today()[0].replace(day=1)
    return MONTHLY_SALES_SQL, [(first - timedelta(days=1)).replace(day=1), first]


def _order_audit():
    order = db().query_one('SELECT MAX(OrderID) AS id FROM OrderHeader')
    return AUDIT_RECORD_SQL.format(key='a.RootID=%s'), ['Order', order['id']]


def _audit_today(view='v_audit_grid'):
    sql, params, _ = GRIDS['audit'].page_sql(STAFF, {'from': _today()[0].date().isoformat()})
    return sql.replace('v_audit_grid a', view + ' a', 1), params


# key: (title, the index the TDD expects, statement builder, run it with EXPLAIN ANALYZE)
PLANS = {
    'orders_page': ('Orders grid, first page', 'ix_order_time (SubmittedAt, OrderID), read newest first',
                    lambda: _orders({}), True),
    'orders_status': ('Orders grid filtered to PENDING', 'ix_order_status_time (StatusCode, SubmittedAt, OrderID)',
                      lambda: _orders({'status': 'PENDING'}), True),
    'orders_customer': ("One customer's orders (My orders)", 'ix_order_customer_time (CustomerID, SubmittedAt, OrderID)',
                        _customer_orders, True),
    'orders_today': ('Orders placed today (dashboard)', 'ix_order_time (SubmittedAt, OrderID), a range of one day',
                     lambda: (PLACED_SQL, list(_today())), True),
    'monthly_sales': ('Shipped sales for last month (RQ-03)', 'ix_shipment_time (DispatchedAt, OrderID), a range of one month',
                      _last_month, True),
    'order_audit': ("The newest order's audit trail", "each history table's record index (order key, HistoryID)",
                    _order_audit, True),
    'audit_today': ("Today's audit changes, previous version from the stored pointer",
                    "each history table's ValidFrom index (ValidFrom, HistoryID)", _audit_today, True),
    'audit_today_lag': ("Today's audit changes, previous version from LAG() (plan only, running it takes seconds)",
                        'none for the changes: each history table is read, sorted and windowed in full before the date filter',
                        lambda: _audit_today('v_audit_grid_lag'), False),
}

# The application changes data only through procedures; these show MySQL refusing the shortcut.
WRITES = [
    ('Set a product price directly', 'UPDATE Product SET CurrentUnitPrice = 0.01 WHERE ProductID = %s'),
    ("Delete a product's history directly", 'DELETE FROM ProductHistory WHERE ProductID = %s'),
]


@bp.get('/control')
@requires('SCREEN', 'CONTROL')
def page():
    return render_template('control.html', title='Control')


@bp.get('/api/control')
@requires('SCREEN', 'CONTROL')
def summary():
    pending = db().query_one("SELECT MAX(OrderID) AS id FROM OrderHeader WHERE StatusCode='PENDING'")
    return ok(plans=[{'key': k, 'title': v[0], 'index': v[1], 'analyze': v[3]} for k, v in PLANS.items()],
              writes=[{'label': label, 'sql': sql} for label, sql in WRITES], pending_order=pending['id'])


@bp.post('/api/control/plan')
@requires('SCREEN', 'CONTROL')
def plan():
    key = body().get('plan')
    if key not in PLANS:
        return invalid({'plan': 'Choose one of the listed queries.'})
    title, index, build, analyze = PLANS[key]
    sql, params = build()
    started = time.perf_counter()
    rows = db().query(('EXPLAIN ANALYZE ' if analyze else 'EXPLAIN FORMAT=TREE ') + sql, params)
    elapsed = time.perf_counter() - started
    return ok(plan=key, title=title, index=index, analyzed=analyze, sql=sql, params=[str(plain(p)) for p in params],
              tree=rows[0]['EXPLAIN'] if rows else '', elapsed_ms=round(elapsed * 1000, 1))


@bp.post('/api/control/direct-writes')
@requires('SCREEN', 'CONTROL')
def direct_writes():
    product = db().query_one('SELECT ProductID, CurrentUnitPrice FROM Product ORDER BY ProductID LIMIT 1')
    history = 'SELECT COUNT(*) AS n FROM ProductHistory WHERE ProductID=%s'
    versions = db().query_one(history, (product['ProductID'],))['n']
    attempts = []
    for label, sql in WRITES:
        refusal = db().try_write(sql, (product['ProductID'],))
        attempts.append({'label': label, 'sql': sql, 'params': [product['ProductID']], 'refused': refusal is not None,
                         'errno': refusal[0] if refusal else None, 'message': refusal[1] if refusal else None})
    after = db().query_one('SELECT CurrentUnitPrice FROM Product WHERE ProductID=%s', (product['ProductID'],))
    return ok(product_id=product['ProductID'], attempts=attempts,
              price_before=product['CurrentUnitPrice'], price_after=after['CurrentUnitPrice'],
              versions_before=versions, versions_after=db().query_one(history, (product['ProductID'],))['n'])


@bp.post('/api/control/unentitled-action')
@requires('SCREEN', 'CONTROL')
def unentitled_action():
    """Ask the workflow procedure, as the signed-in administrator, to mark an order ready. The web
    application would never offer this; calling the procedure directly shows the database refusing it."""
    try:
        order_id = int(body().get('order_id'))
    except (TypeError, ValueError):
        return invalid({'order_id': 'Enter an order number.'})
    status = 'SELECT StatusCode FROM OrderHeader WHERE OrderID=%s'
    before = db().query_one(status, (order_id,))
    if before is None:
        return jsonify(meta().error('not_found:order') | {'outcome': 'error'}), 404
    code = None
    try:
        db().call('sp_order_action', session['token'], g.context, order_id, 'MARK_READY', '{}', retry=False)
    except DatabaseError as exc:
        code = exc.code
    rejection = db().query_one('SELECT OccurredAt, OperationName, ErrorCode, ContextReference FROM RejectedOperation '
                               'WHERE ContextReference=%s', (g.context,))
    return ok(order_id=order_id, action='MARK_READY', role=current_user().role, refused=code is not None, code=code,
              error=meta().error(code) if code else None, status_before=before['StatusCode'],
              status_after=db().query_one(status, (order_id,))['StatusCode'], rejection=rejection, reference=g.context)
